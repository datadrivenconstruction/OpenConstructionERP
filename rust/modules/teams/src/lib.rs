//! Teams: the teams of a project, their members, the records kept to a team and who can open them.
//!
//! Every answer of a demo install that would mask a person stays in Python.

mod check;
mod entry;
mod line;
mod roster;
mod write;

use std::collections::{BTreeMap, BTreeSet};

use http::StatusCode;
use oe_core::{Access, Ctx, Module, Outcome, Principal, Refusal, Reply, Rule, State, Stop, ask, moment, projects};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::PgConnection;

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: None, rule: Rule::Shared };
    let by_team = Access::NoProject { permission: None, reason: "the handler checks the project the team belongs to" };
    let module = Module::new("teams")
        .shipped("get_roster_vocabulary", "/api/v1/teams/roster/vocabulary/", Access::SignedIn)
        .shipped("get_roster_vocabulary_bare", "/api/v1/teams/roster/vocabulary", Access::SignedIn)
        .shipped("list_entity_types", "/api/v1/teams/entity-types/", Access::SignedIn)
        .shipped("list_entity_types_bare", "/api/v1/teams/entity-types", Access::SignedIn)
        .get("by_query", "/api/v1/teams/", of_project, State::On, list)
        .reading(|ctx| ask::flag(ctx, "include_inactive").map(drop))
        .get("by_query_bare", "/api/v1/teams", of_project, State::On, list)
        .reading(|ctx| ask::flag(ctx, "include_inactive").map(drop))
        .get("list", "/api/v1/teams/project/{project_id}", of_project, State::On, list)
        .reading(|ctx| ask::flag(ctx, "include_inactive").map(drop))
        .get("list_slash", "/api/v1/teams/project/{project_id}/", of_project, State::On, list)
        .reading(|ctx| ask::flag(ctx, "include_inactive").map(drop))
        .get("members", "/api/v1/teams/{team_id}/members", by_team, State::On, members)
        .get("members_slash", "/api/v1/teams/{team_id}/members/", by_team, State::On, members)
        .get("visibility", "/api/v1/teams/{team_id}/visibility", by_team, State::On, visibility)
        .get("visibility_slash", "/api/v1/teams/{team_id}/visibility/", by_team, State::On, visibility)
        .get("state", STATE, of_project, State::On, state)
        .get("state_slash", STATE_SLASH, of_project, State::On, state)
        .get("restricted", "/api/v1/teams/project/{project_id}/restricted", of_project, State::On, restricted)
        .get("restricted_slash", "/api/v1/teams/project/{project_id}/restricted/", of_project, State::On, restricted)
        .get("matrix", "/api/v1/teams/project/{project_id}/access-matrix", of_project, State::On, matrix)
        .get("matrix_slash", "/api/v1/teams/project/{project_id}/access-matrix/", of_project, State::On, matrix)
        .get("roster", "/api/v1/teams/project/{project_id}/roster", of_project, State::On, roster::list)
        .get("roster_slash", "/api/v1/teams/project/{project_id}/roster/", of_project, State::On, roster::list)
        .get(
            "roster_summary",
            "/api/v1/teams/project/{project_id}/roster/summary",
            of_project,
            State::On,
            roster::summary,
        )
        .get(
            "roster_summary_slash",
            "/api/v1/teams/project/{project_id}/roster/summary/",
            of_project,
            State::On,
            roster::summary,
        )
        .get(
            "roster_candidates",
            "/api/v1/teams/project/{project_id}/roster/candidates",
            of_project,
            State::On,
            roster::candidates,
        )
        .get(
            "roster_candidates_slash",
            "/api/v1/teams/project/{project_id}/roster/candidates/",
            of_project,
            State::On,
            roster::candidates,
        )
        .get("validate", "/api/v1/teams/project/{project_id}/validate", of_project, State::On, check::report)
        .get("validate_slash", "/api/v1/teams/project/{project_id}/validate/", of_project, State::On, check::report);
    line::routes(entry::routes(write::routes(module)))
}

const STATE: &str = "/api/v1/teams/project/{project_id}/visibility/{entity_type}/{entity_id}";
const STATE_SLASH: &str = "/api/v1/teams/project/{project_id}/visibility/{entity_type}/{entity_id}/";

/// The record kinds that can be kept to a team. Python refuses any other with its own words.
const KINDS: [&str; 21] = [
    "boq",
    "boq_section",
    "document",
    "drawing",
    "model",
    "cost_estimate",
    "tender_package",
    "bid",
    "contract",
    "variation",
    "change_order",
    "invoice",
    "subcontractor",
    "rfi",
    "correspondence",
    "meeting",
    "risk",
    "daily_diary",
    "punch_item",
    "inspection",
    "interface",
];
/// The only kind whose owning module hides the restricted records so far.
const ENFORCED: &str = "interface";

/// One team per row with its memberships, as the JSON Python answers with. The flag says whether
/// Python would accept the stored names and metadata.
macro_rules! teams {
    ($which:literal) => {
        concat!(
            "SELECT json_build_object('id', t.id, 'project_id', t.project_id, 'name', t.name, ",
            "'name_translations', t.name_translations, ",
            "'description', CASE WHEN json_typeof((t.metadata::json) -> 'description') = 'string' ",
            "THEN t.metadata::json ->> 'description' ELSE '' END, ",
            "'kind', CASE WHEN json_typeof((t.metadata::json) -> 'kind') = 'string' AND t.metadata::json ->> 'kind' IN ",
            "('internal', 'client', 'subcontractor', 'consultant', 'supplier', 'authority') ",
            "THEN t.metadata::json ->> 'kind' ELSE 'internal' END, ",
            "'sort_order', t.sort_order, 'is_default', t.is_default, 'is_active', t.is_active, 'metadata', t.metadata, ",
            "'memberships', coalesce((SELECT json_agg(json_build_object('id', m.id, 'team_id', m.team_id, ",
            "'user_id', m.user_id, 'role', m.role, 'email', '', 'full_name', '', 'is_active', true, 'created_at', ",
            moment!("m.created_at"),
            ")) FROM oe_teams_membership m WHERE m.team_id = t.id), '[]'::json), ",
            "'member_count', (SELECT count(*) FROM oe_teams_membership m WHERE m.team_id = t.id), ",
            "'restricted_record_count', (SELECT count(*) FROM oe_teams_visibility v WHERE v.team_id = t.id), ",
            "'created_at', ",
            moment!("t.created_at"),
            ", 'updated_at', ",
            moment!("t.updated_at"),
            ")::text, ",
            "coalesce(json_typeof(t.metadata::json) = 'object', false) AND CASE ",
            "WHEN t.name_translations IS NULL OR json_typeof(t.name_translations::json) = 'null' THEN true ",
            "WHEN json_typeof(t.name_translations::json) = 'object' THEN NOT EXISTS ",
            "(SELECT 1 FROM json_each(t.name_translations::json) e WHERE json_typeof(e.value) <> 'string') ",
            "ELSE false END ",
            "FROM oe_teams_team t WHERE ",
            $which
        )
    };
}

const TEAMS: &str = teams!("t.project_id = $1 AND (t.is_active OR $2) ORDER BY t.sort_order, t.name");
/// The same for one team by its id.
const TEAM: &str = teams!("t.id = $1");

/// A row of [`TEAMS`], if Python would accept what it holds.
fn team_read(body: &str, sound: bool) -> Result<Value, Stop> {
    let read = sound.then(|| serde_json::from_str::<Value>(body).ok()).flatten();
    read.ok_or(Stop::Forward("a team that Python reads its own way"))
}

async fn list(ctx: Ctx, _user: Principal) -> Outcome {
    let rows: Vec<(String, bool)> = sqlx::query_as(TEAMS)
        .bind(ctx.project()?)
        .bind(ask::flag(&ctx, "include_inactive")?.unwrap_or(false))
        .fetch_all(&ctx.pool)
        .await?;
    let teams = rows.iter().map(|(body, sound)| team_read(body, *sound)).collect::<Result<Vec<_>, Stop>>()?;
    Reply::json(&teams)
}

/// A demo install masks other people, which only Python does.
fn unmasked() -> Result<(), Stop> {
    let demo = std::env::var("OE_DEMO_MODE").unwrap_or_default().to_lowercase();
    if matches!(demo.as_str(), "1" | "true" | "yes") {
        return Err(Stop::Forward("a demo install masks other people"));
    }
    Ok(())
}

/// The team of the path, after the check of its project.
async fn team_of<'a>(ctx: &'a Ctx, user: &Principal) -> Result<&'a str, Stop> {
    let team = ctx.id("team_id")?;
    let project: Option<String> = sqlx::query_scalar("SELECT project_id::text FROM oe_teams_team WHERE id = $1")
        .bind(team)
        .fetch_optional(&ctx.pool)
        .await?;
    let missing = || Stop::from(Refusal::new(StatusCode::NOT_FOUND, "Team not found"));
    match projects::check(&ctx.pool, project.as_deref().ok_or_else(missing)?, user, Rule::Shared).await {
        Err(Stop::Refuse(refusal)) if refusal.status == StatusCode::NOT_FOUND => Err(missing()),
        other => other.map(|()| team),
    }
}

fn read(rows: Vec<String>) -> Result<Vec<Value>, Stop> {
    let parsed = rows.iter().map(|text| serde_json::from_str(text)).collect::<Result<_, _>>();
    parsed.map_err(|_| Stop::Forward("a row Rust cannot write"))
}

async fn members(ctx: Ctx, user: Principal) -> Outcome {
    let team = team_of(&ctx, &user).await?;
    unmasked()?;
    let rows: Vec<String> = sqlx::query_scalar(concat!(
        "SELECT json_build_object('id', m.id, 'team_id', m.team_id, 'user_id', m.user_id, 'role', m.role, ",
        "'email', coalesce(u.email, ''), 'full_name', coalesce(u.full_name, ''), ",
        "'is_active', coalesce(u.is_active, false), 'created_at', ",
        moment!("m.created_at"),
        ")::text FROM oe_teams_membership m LEFT JOIN oe_users_user u ON u.id = m.user_id ",
        "WHERE m.team_id = $1 ORDER BY m.created_at"
    ))
    .bind(team)
    .fetch_all(&ctx.pool)
    .await?;
    Reply::json(&read(rows)?)
}

async fn visibility(ctx: Ctx, user: Principal) -> Outcome {
    let team = team_of(&ctx, &user).await?;
    let rows: Vec<String> = sqlx::query_scalar(concat!(
        "SELECT json_build_object('id', v.id, 'entity_type', v.entity_type, 'entity_id', v.entity_id, ",
        "'team_id', v.team_id, 'created_at', ",
        moment!("v.created_at"),
        ")::text FROM oe_teams_visibility v WHERE v.team_id = $1 ORDER BY v.entity_type, v.entity_id"
    ))
    .bind(team)
    .fetch_all(&ctx.pool)
    .await?;
    Reply::json(&read(rows)?)
}

#[derive(Serialize)]
struct TeamRef {
    team_id: String,
    name: String,
    kind: String,
    is_active: bool,
    member_count: i64,
}

#[derive(sqlx::FromRow)]
struct Holding {
    id: String,
    name: String,
    /// The kind as Python words it, or none where it prints a value that is no text.
    kind: Option<String>,
    is_active: bool,
    sort_order: i32,
    member_count: i64,
}

async fn state(ctx: Ctx, user: Principal) -> Outcome {
    let project = ctx.project()?;
    let kind = ctx.word("entity_type")?;
    let entity = ctx.word("entity_id")?;
    if !KINDS.contains(&kind) || entity.contains('\0') {
        return Err(Stop::Forward("Python words the refusal of an unknown record kind"));
    }
    let mut db = ctx.pool.acquire().await?;
    Reply::json(&state_of(&mut db, &user, project, kind, entity).await?)
}

/// Who can open one record, as Python describes it.
async fn state_of(
    db: &mut PgConnection,
    user: &Principal,
    project: &str,
    kind: &str,
    entity: &str,
) -> Result<Value, Stop> {
    let restricted: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_teams_visibility v JOIN oe_teams_team t ON t.id = v.team_id \
         WHERE t.project_id = $1 AND v.entity_type = $2 AND v.entity_id = $3",
    )
    .bind(project)
    .bind(kind)
    .bind(entity)
    .fetch_one(&mut *db)
    .await?;
    let restricted = restricted > 0;
    let mut teams: Vec<Holding> = sqlx::query_as(
        "SELECT t.id::text AS id, t.name, t.is_active, t.sort_order, \
         CASE WHEN t.metadata::json ->> 'kind' IS NULL THEN 'internal' \
              WHEN json_typeof(t.metadata::json -> 'kind') <> 'string' THEN NULL \
              WHEN t.metadata::json ->> 'kind' = '' THEN 'internal' \
              ELSE t.metadata::json ->> 'kind' END AS kind, \
         (SELECT count(*) FROM oe_teams_membership m WHERE m.team_id = t.id) AS member_count \
         FROM oe_teams_team t WHERE t.project_id = $1 AND t.id IN \
         (SELECT v.team_id FROM oe_teams_visibility v WHERE v.entity_type = $2 AND v.entity_id = $3)",
    )
    .bind(project)
    .bind(kind)
    .bind(entity)
    .fetch_all(&mut *db)
    .await?;
    teams.sort_by(|a, b| (a.sort_order, &a.name).cmp(&(b.sort_order, &b.name)));
    let held: Vec<&str> = teams.iter().map(|team| team.id.as_str()).collect();
    let viewers: i64 =
        sqlx::query_scalar("SELECT count(DISTINCT user_id) FROM oe_teams_membership WHERE team_id = ANY($1)")
            .bind(&held)
            .fetch_one(&mut *db)
            .await?;
    let owner_or_admin: bool = user.is_admin()
        || sqlx::query_scalar("SELECT coalesce(owner_id::text = $2, false) FROM oe_projects_project WHERE id = $1")
            .bind(project)
            .bind(&user.id)
            .fetch_optional(&mut *db)
            .await?
            .unwrap_or(false);
    let own: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_teams_membership WHERE user_id = $1 AND team_id = ANY($2))",
    )
    .bind(&user.id)
    .bind(&held)
    .fetch_one(&mut *db)
    .await?;
    let can_see = !restricted || owner_or_admin || own;
    let teams = teams
        .into_iter()
        .map(|team| {
            Ok(TeamRef {
                team_id: team.id,
                name: team.name,
                kind: team.kind.ok_or(Stop::Forward("a team kind that is no text"))?,
                is_active: team.is_active,
                member_count: team.member_count,
            })
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    Ok(json!({
        "entity_type": kind,
        "entity_id": entity,
        "project_id": project,
        "restricted": restricted,
        "teams": teams,
        "viewer_count": viewers,
        "enforced": kind == ENFORCED,
        "caller_can_see": can_see,
    }))
}

/// One record kept to one team.
#[derive(sqlx::FromRow)]
struct Grant {
    entity_type: String,
    entity_id: String,
    team_id: String,
    name: String,
    sort_order: i32,
}

async fn grants(ctx: &Ctx, project: &str, kind: Option<&str>) -> Result<Vec<Grant>, Stop> {
    let rows = sqlx::query_as(
        "SELECT v.entity_type, v.entity_id, t.id::text AS team_id, t.name, t.sort_order \
         FROM oe_teams_visibility v JOIN oe_teams_team t ON t.id = v.team_id \
         WHERE t.project_id = $1 AND ($2::text IS NULL OR v.entity_type = $2) \
         ORDER BY v.entity_type, v.entity_id",
    )
    .bind(project)
    .bind(kind)
    .fetch_all(&ctx.pool)
    .await?;
    Ok(rows)
}

/// The grants by record, in the order Python sorts the records.
fn by_record(grants: Vec<Grant>) -> BTreeMap<(String, String), Vec<Grant>> {
    let mut records: BTreeMap<(String, String), Vec<Grant>> = BTreeMap::new();
    for grant in grants {
        records.entry((grant.entity_type.clone(), grant.entity_id.clone())).or_default().push(grant);
    }
    records
}

#[derive(Serialize)]
struct Restricted {
    entity_type: String,
    entity_id: String,
    team_ids: Vec<String>,
    team_names: Vec<String>,
    viewer_count: usize,
    enforced: bool,
}

async fn restricted(ctx: Ctx, _user: Principal) -> Outcome {
    let project = ctx.project()?;
    let kind = ctx.query("entity_type");
    if kind.is_some_and(|kind| !KINDS.contains(&kind)) {
        return Err(Stop::Forward("Python words the refusal of an unknown record kind"));
    }
    let grants = grants(&ctx, project, kind).await?;
    let memberships: Vec<(String, String)> = sqlx::query_as(
        "SELECT m.team_id::text, m.user_id::text FROM oe_teams_membership m \
         JOIN oe_teams_team t ON t.id = m.team_id WHERE t.project_id = $1",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?;
    let rows: Vec<Restricted> = by_record(grants)
        .into_iter()
        .map(|((entity_type, entity_id), mut teams)| {
            teams.sort_by(|a, b| (a.sort_order, &a.name).cmp(&(b.sort_order, &b.name)));
            let viewers: BTreeSet<&str> = memberships
                .iter()
                .filter(|(team, _)| teams.iter().any(|held| held.team_id == *team))
                .map(|(_, user)| user.as_str())
                .collect();
            Restricted {
                enforced: entity_type == ENFORCED,
                viewer_count: viewers.len(),
                team_ids: teams.iter().map(|team| team.team_id.clone()).collect(),
                team_names: teams.into_iter().map(|team| team.name).collect(),
                entity_type,
                entity_id,
            }
        })
        .collect();
    Reply::json(&rows)
}

#[derive(sqlx::FromRow)]
struct Seat {
    user_id: String,
    role: String,
    team_id: String,
    name: String,
    email: String,
    full_name: String,
    admin: bool,
    owner: bool,
}

#[derive(Serialize)]
struct Person {
    user_id: String,
    email: String,
    full_name: String,
    is_project_owner: bool,
    is_system_admin: bool,
    team_ids: Vec<String>,
    team_names: Vec<String>,
    roles: Vec<String>,
    visible_restricted_count: usize,
    hidden_restricted_count: usize,
}

impl Person {
    fn sort_key(&self) -> &str {
        [&self.full_name, &self.email, &self.user_id].into_iter().find(|text| !text.is_empty()).map_or("", |v| v)
    }
}

async fn matrix(ctx: Ctx, _user: Principal) -> Outcome {
    let project = ctx.project()?;
    unmasked()?;
    let records = by_record(grants(&ctx, project, None).await?);
    let seats: Vec<Seat> = sqlx::query_as(
        "SELECT m.user_id::text AS user_id, m.role, t.id::text AS team_id, t.name, \
         coalesce(u.email, '') AS email, coalesce(u.full_name, '') AS full_name, \
         coalesce(u.role = 'admin', false) AS admin, coalesce(p.owner_id::text = m.user_id::text, false) AS owner \
         FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
         LEFT JOIN oe_users_user u ON u.id = m.user_id \
         LEFT JOIN oe_projects_project p ON p.id = t.project_id \
         WHERE t.project_id = $1 ORDER BY t.sort_order, t.name, m.created_at",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?;
    let mut people: Vec<Person> = Vec::new();
    for seat in seats {
        let at = people.iter().position(|person| person.user_id == seat.user_id).unwrap_or_else(|| {
            people.push(Person {
                user_id: seat.user_id,
                email: seat.email,
                full_name: seat.full_name,
                is_project_owner: seat.owner,
                is_system_admin: seat.admin,
                team_ids: Vec::new(),
                team_names: Vec::new(),
                roles: Vec::new(),
                visible_restricted_count: 0,
                hidden_restricted_count: 0,
            });
            people.len() - 1
        });
        let person = &mut people[at];
        person.team_ids.push(seat.team_id);
        person.team_names.push(seat.name);
        if !person.roles.contains(&seat.role) {
            person.roles.push(seat.role);
        }
    }
    for person in &mut people {
        let all = person.is_project_owner || person.is_system_admin;
        let visible = records
            .values()
            .filter(|teams| all || teams.iter().any(|held| person.team_ids.contains(&held.team_id)))
            .count();
        person.visible_restricted_count = visible;
        person.hidden_restricted_count = records.len() - visible;
    }
    people.sort_by(|a, b| a.sort_key().cmp(b.sort_key()));
    Reply::json(&json!({
        "project_id": project,
        "restricted_record_count": records.len(),
        "members": people,
    }))
}
