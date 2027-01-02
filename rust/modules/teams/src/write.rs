//! Opening, changing and deleting teams, who is in them, and which records are kept to them. All of
//! it is for the owner of the project and for administrators.

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule,
    State, Stop, Update, Written,
    body::{flag, id, list, record, stripped, whole},
    json::dumps,
    moment, new_id, projects,
};
use serde_json::{Map, Value, json};
use sqlx::PgConnection;

use crate::{KINDS, STATE, STATE_SLASH, TEAM, state_of, team_read};

const KIND: [&str; 6] = ["internal", "client", "subcontractor", "consultant", "supplier", "authority"];
pub(crate) const ROLES: [&str; 6] = ["member", "lead", "estimator", "viewer", "owner", "project_manager"];

const ONE: &str = "/api/v1/teams/{team_id}";
const ONE_SLASH: &str = "/api/v1/teams/{team_id}/";
const MEMBERS: &str = "/api/v1/teams/{team_id}/members";
const MEMBERS_SLASH: &str = "/api/v1/teams/{team_id}/members/";
const MEMBER: &str = "/api/v1/teams/{team_id}/members/{member_user_id}";
const MEMBER_SLASH: &str = "/api/v1/teams/{team_id}/members/{member_user_id}/";
const KEPT: &str = "/api/v1/teams/{team_id}/visibility";
const KEPT_SLASH: &str = "/api/v1/teams/{team_id}/visibility/";
const KEPT_ONE: &str = "/api/v1/teams/{team_id}/visibility/{entity_type}/{entity_id}";
const KEPT_ONE_SLASH: &str = "/api/v1/teams/{team_id}/visibility/{entity_type}/{entity_id}/";

pub fn routes(module: Module) -> Module {
    let in_body = Access::ProjectInBody { permission: None, rule: Rule::Shared };
    let by_record =
        Access::NoProject { permission: None, reason: "the kind comes first, the handler checks the project" };
    let by_team = Access::NoProject { permission: None, reason: "the handler checks the project the team belongs to" };
    module
        .write_body("create_team", Method::POST, "/api/v1/teams/", in_body, State::On, create)
        .write_body("create_team_bare", Method::POST, "/api/v1/teams", in_body, State::On, create)
        .write_body("update_team", Method::PATCH, ONE, by_team, State::On, change_team)
        .write_body("update_team_slash", Method::PATCH, ONE_SLASH, by_team, State::On, change_team)
        .write("delete_team", Method::DELETE, ONE, by_team, State::On, delete_team)
        .write("delete_team_slash", Method::DELETE, ONE_SLASH, by_team, State::On, delete_team)
        .write_body("add_member", Method::POST, MEMBERS, by_team, State::On, add_member)
        .write_body("add_member_slash", Method::POST, MEMBERS_SLASH, by_team, State::On, add_member)
        .write_body("update_member_role", Method::PATCH, MEMBER, by_team, State::On, change_role)
        .write_body("update_member_role_slash", Method::PATCH, MEMBER_SLASH, by_team, State::On, change_role)
        .write("remove_member", Method::DELETE, MEMBER, by_team, State::On, remove_member)
        .write("remove_member_slash", Method::DELETE, MEMBER_SLASH, by_team, State::On, remove_member)
        .write_body("grant_visibility", Method::POST, KEPT, by_team, State::On, grant)
        .write_body("grant_visibility_slash", Method::POST, KEPT_SLASH, by_team, State::On, grant)
        .write("revoke_visibility", Method::DELETE, KEPT_ONE, by_team, State::On, revoke)
        .write("revoke_visibility_slash", Method::DELETE, KEPT_ONE_SLASH, by_team, State::On, revoke)
        .write_body("set_entity_visibility", Method::PUT, STATE, by_record, State::On, set_state)
        .write_body("set_entity_visibility_slash", Method::PUT, STATE_SLASH, by_record, State::On, set_state)
}

pub(crate) fn refuse(status: StatusCode, text: &'static str) -> Stop {
    Refusal::new(status, text).into()
}

/// A text without the control characters the schemas refuse.
pub(crate) fn clean(least: usize, most: usize) -> impl Fn(&Value) -> Option<String> {
    move |value| {
        let plain = |text: &String| !text.chars().any(|c| c.is_ascii_control() && !matches!(c, '\t' | '\n' | '\r'));
        stripped(least, most)(value).filter(plain)
    }
}

fn word(allowed: &'static [&'static str]) -> impl Fn(&Value) -> Option<String> {
    move |value| stripped(0, usize::MAX)(value).filter(|text| allowed.contains(&text.as_str()))
}

/// `dict[str, str]` whose texts need no stripping.
fn names(value: &Value) -> Option<Map<String, Value>> {
    let bare = |name: &Value| stripped(0, usize::MAX)(name).is_some_and(|text| name == &text);
    record(value).filter(|names| names.values().all(bare))
}

fn audit(team: &str, action: &'static str, metadata: Value) -> Activity {
    let metadata = match metadata {
        Value::Object(fields) => fields,
        _ => Map::new(),
    };
    Activity { entity_type: "team", entity_id: team.to_owned(), action, module: None, metadata }
}

fn event(name: &'static str, about: &str, data: Value) -> Event {
    Event { name, source_module: "oe_teams", object: format!("team:{about}"), data }
}

/// `_assert_project_admin`, for somebody who can open the project.
pub(crate) async fn may_change(db: &mut PgConnection, user: &Principal, project: &str) -> Result<(), Stop> {
    let owner: bool = user.is_admin()
        || sqlx::query_scalar("SELECT coalesce(owner_id::text = $2, false) FROM oe_projects_project WHERE id = $1")
            .bind(project)
            .bind(&user.id)
            .fetch_optional(db)
            .await?
            .unwrap_or(false);
    let refused = "Only the project owner or a system admin may change teams on this project";
    if owner { Ok(()) } else { Err(refuse(StatusCode::FORBIDDEN, refused)) }
}

/// The team of the path, locked, and its project, which the user may change.
async fn held<'c>(ctx: &'c Ctx, user: &Principal, change: &mut Change) -> Result<(&'c str, String), Stop> {
    let team = ctx.id("team_id")?;
    let missing = || refuse(StatusCode::NOT_FOUND, "Team not found");
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id::text FROM oe_teams_team WHERE id = $1 FOR UPDATE")
            .bind(team)
            .fetch_optional(change.db())
            .await?;
    let project = project.ok_or_else(missing)?;
    match projects::check(&ctx.pool, &project, user, Rule::Shared).await {
        Err(Stop::Refuse(refusal)) if refusal.status == StatusCode::NOT_FOUND => return Err(missing()),
        other => other?,
    }
    may_change(change.db(), user, &project).await?;
    Ok((team, project))
}

/// The team as a write answers it: nobody counts the records, and what was sent keeps its order.
async fn shown(
    db: &mut PgConnection,
    team: &str,
    names: Option<Value>,
    metadata: Option<Map<String, Value>>,
) -> Result<Value, Stop> {
    let (body, sound): (String, bool) = sqlx::query_as(TEAM).bind(team).fetch_one(db).await?;
    let mut row = team_read(&body, sound)?;
    row["restricted_record_count"] = Value::Null;
    if let Some(names) = names {
        row["name_translations"] = names;
    }
    if let Some(metadata) = metadata {
        row["metadata"] = Value::Object(metadata);
    }
    Ok(row)
}

/// One default team per project: the others give the flag up.
async fn only_default(db: &mut PgConnection, project: &str, team: &str) -> Result<(), Stop> {
    sqlx::query(
        "UPDATE oe_teams_team SET is_default = false, updated_at = clock_timestamp() \
         WHERE project_id = $1 AND id <> $2 AND is_default",
    )
    .bind(project)
    .bind(team)
    .execute(db)
    .await?;
    Ok(())
}

/// `_fold_team_meta`: an empty description is no description.
fn folded(metadata: &mut Map<String, Value>, kind: Option<String>, description: Option<String>) {
    if let Some(kind) = kind {
        metadata.insert("kind".to_owned(), kind.into());
    }
    match description {
        Some(text) if text.is_empty() => drop(metadata.shift_remove("description")),
        Some(text) => drop(metadata.insert("description".to_owned(), text.into())),
        None => {}
    }
}

struct NewTeam {
    project: String,
    name: String,
    names: Value,
    kind: String,
    order: i32,
    default: bool,
    metadata: Map<String, Value>,
}

fn order(value: &Value) -> Option<i32> {
    whole(0, i64::from(i32::MAX))(value).and_then(|order| i32::try_from(order).ok())
}

impl Input for NewTeam {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let kind = fields.get("kind", word(&KIND))?.or("internal".to_owned())?;
        let description = fields.get("description", clean(0, 2000))?.or(String::new())?;
        let mut metadata = fields.get("metadata", record)?.or(Map::new())?;
        folded(&mut metadata, Some(kind.clone()), Some(description));
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            name: fields.get("name", clean(1, 255))?.required()?,
            names: fields.get("name_translations", names)?.optional().map_or(Value::Null, Value::Object),
            kind,
            order: fields.get("sort_order", order)?.or(0)?,
            default: fields.get("is_default", flag)?.or(false)?,
            metadata,
        })
    }
}

async fn create(_: Ctx, user: Principal, new: NewTeam, mut change: Change) -> Result<Written, Stop> {
    may_change(change.db(), &user, &new.project).await?;
    let team = new_id();
    sqlx::query(
        "INSERT INTO oe_teams_team (id, created_at, updated_at, project_id, name, name_translations, sort_order, \
         is_default, is_active, metadata) SELECT $1, t, t, $2, $3, $4::text::json, $5, $6, true, $7::text::json \
         FROM clock_timestamp() t",
    )
    .bind(&team)
    .bind(&new.project)
    .bind(&new.name)
    .bind(dumps(&new.names))
    .bind(new.order)
    .bind(new.default)
    .bind(dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await?;
    if new.default {
        only_default(change.db(), &new.project, &team).await?;
    }
    let answer = shown(change.db(), &team, Some(new.names), Some(new.metadata)).await?;
    let noted = json!({"project_id": new.project, "name": new.name, "kind": new.kind});
    let history = History::Rows(vec![audit(&team, "created", noted)]);
    let data = json!({"team_id": team, "project_id": new.project, "actor_id": user.id});
    let events = Events::Send(vec![event("teams.team.created", &team, data)]);
    Ok(change.done(Reply::json(&answer)?.created(), history, events))
}

struct Patch {
    name: Option<String>,
    names: Option<Value>,
    order: Option<i32>,
    default: Option<bool>,
    active: Option<bool>,
    /// Whether the stored metadata is written again.
    touched: bool,
    metadata: Option<Map<String, Value>>,
    kind: Option<String>,
    description: Option<String>,
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fn given<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
            sent.map(|value| value.ok_or(Stop::Forward("a null where the column takes none"))).transpose()
        }
        let metadata = fields.get("metadata", record)?.sent();
        let kind = fields.get("kind", word(&KIND))?.sent();
        let description = fields.get("description", clean(0, 2000))?.sent();
        let names = fields.get("name_translations", names)?.sent();
        Ok(Self {
            name: given(fields.get("name", clean(1, 255))?.sent())?,
            names: names.map(|names| names.map_or(Value::Null, Value::Object)),
            order: given(fields.get("sort_order", order)?.sent())?,
            default: given(fields.get("is_default", flag)?.sent())?,
            active: given(fields.get("is_active", flag)?.sent())?,
            touched: metadata.is_some() || kind.is_some() || description.is_some(),
            metadata: metadata.map(Option::unwrap_or_default),
            kind: kind.flatten(),
            description: description.flatten(),
        })
    }
}

async fn change_team(ctx: Ctx, user: Principal, sent: Patch, mut change: Change) -> Result<Written, Stop> {
    let (team, project) = held(&ctx, &user, &mut change).await?;
    let mut update = Update::new("oe_teams_team");
    let mut fields: Vec<&str> = Vec::new();
    if let Some(name) = sent.name {
        update.put("name", name, "");
        fields.push("name");
    }
    if let Some(names) = &sent.names {
        update.put("name_translations", dumps(names), "::text::json");
        fields.push("name_translations");
    }
    if let Some(order) = sent.order {
        update.put("sort_order", order, "");
        fields.push("sort_order");
    }
    if let Some(default) = sent.default {
        update.put("is_default", default, "");
        fields.push("is_default");
    }
    if let Some(active) = sent.active {
        update.put("is_active", active, "");
        fields.push("is_active");
    }
    let mut metadata = None;
    if sent.touched {
        let mut fresh = match sent.metadata {
            Some(fresh) => fresh,
            None => {
                let stored: String = sqlx::query_scalar("SELECT metadata::text FROM oe_teams_team WHERE id = $1")
                    .bind(team)
                    .fetch_one(change.db())
                    .await?;
                oe_core::json::record(&stored)?
            }
        };
        folded(&mut fresh, sent.kind, sent.description);
        update.put("metadata", dumps(&Value::Object(fresh.clone())), "::text::json");
        fields.push("metadata_");
        metadata = Some(fresh);
    }
    if fields.is_empty() {
        let answer = shown(change.db(), team, None, None).await?;
        let nothing = "nothing was sent";
        return Ok(change.done(Reply::json(&answer)?, History::Silent(nothing), Events::Silent(nothing)));
    }
    update.run(team, change.db()).await?;
    if sent.default == Some(true) {
        only_default(change.db(), &project, team).await?;
    }
    let answer = shown(change.db(), team, sent.names, metadata).await?;
    let history = History::Rows(vec![audit(team, "updated", json!({"fields": fields}))]);
    let data = json!({"team_id": team, "project_id": project, "fields": fields, "actor_id": user.id});
    Ok(change.done(Reply::json(&answer)?, history, Events::Send(vec![event("teams.team.updated", team, data)])))
}

async fn delete_team(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (team, project) = held(&ctx, &user, &mut change).await?;
    // With a column no index has, so that the rows come in the order Python reads them in.
    let members: Vec<(String, String)> =
        sqlx::query_as("SELECT user_id::text, role FROM oe_teams_membership WHERE team_id = $1")
            .bind(team)
            .fetch_all(change.db())
            .await?;
    let members: Vec<String> = members.into_iter().map(|(user, _)| user).collect();
    let detached = sqlx::query(
        "UPDATE oe_teams_roster_member SET team_id = NULL, updated_at = clock_timestamp() WHERE team_id = $1",
    )
    .bind(team)
    .execute(change.db())
    .await?
    .rows_affected();
    sqlx::query("DELETE FROM oe_teams_membership WHERE team_id = $1").bind(team).execute(change.db()).await?;
    let released = sqlx::query("DELETE FROM oe_teams_visibility WHERE team_id = $1")
        .bind(team)
        .execute(change.db())
        .await?
        .rows_affected();
    sqlx::query("DELETE FROM oe_teams_team WHERE id = $1").bind(team).execute(change.db()).await?;
    let noted = json!({
        "project_id": project, "member_count": members.len(), "released_restrictions": released,
        "detached_roster_lines": detached,
    });
    let history = History::Rows(vec![audit(team, "deleted", noted)]);
    let data = json!({
        "team_id": team, "project_id": project, "affected_user_ids": members, "released_restrictions": released,
        "actor_id": user.id,
    });
    Ok(change.done(Reply::nothing(), history, Events::Send(vec![event("teams.team.deleted", team, data)])))
}

struct Joining {
    user: String,
    role: String,
}

impl Input for Joining {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            user: fields.get("user_id", id)?.required()?,
            role: fields.get("role", word(&ROLES))?.or("member".to_owned())?,
        })
    }
}

/// A membership as a write answers it, without the person's name.
const MEMBERSHIP: &str = concat!(
    "SELECT json_build_object('id', m.id, 'team_id', m.team_id, 'user_id', m.user_id, 'role', m.role, ",
    "'email', '', 'full_name', '', 'is_active', true, 'created_at', ",
    moment!("m.created_at"),
    ")::text FROM oe_teams_membership m WHERE m.team_id = $1 AND m.user_id = $2"
);

async fn membership(db: &mut PgConnection, team: &str, person: &str) -> Result<Option<Value>, Stop> {
    let row: Option<String> = sqlx::query_scalar(MEMBERSHIP).bind(team).bind(person).fetch_optional(db).await?;
    row.map(|text| serde_json::from_str(&text).map_err(|_| Stop::Forward("a row Rust cannot write"))).transpose()
}

/// `add_member` after the check of who asks, with what it leaves in the history and on the bus.
pub(crate) async fn join(
    db: &mut PgConnection,
    user: &Principal,
    (team, project): (&str, &str),
    (person, role): (&str, &str),
) -> Result<(Value, Activity, Event), Stop> {
    let active: Option<bool> = sqlx::query_scalar("SELECT is_active FROM oe_users_user WHERE id = $1")
        .bind(person)
        .fetch_optional(&mut *db)
        .await?;
    if !active.ok_or_else(|| refuse(StatusCode::NOT_FOUND, "User not found"))? {
        return Err(refuse(StatusCode::BAD_REQUEST, "Cannot add a deactivated user to a team"));
    }
    let added = sqlx::query(
        "INSERT INTO oe_teams_membership (id, created_at, updated_at, team_id, user_id, role) \
         SELECT $1, t, t, $2, $3, $4 FROM clock_timestamp() t ON CONFLICT (team_id, user_id) DO NOTHING",
    )
    .bind(new_id())
    .bind(team)
    .bind(person)
    .bind(role)
    .execute(&mut *db)
    .await?;
    if added.rows_affected() == 0 {
        return Err(refuse(StatusCode::CONFLICT, "User is already a member of this team"));
    }
    let answer = membership(db, team, person).await?.ok_or(Stop::Forward("no such membership"))?;
    let noted = audit(team, "member_added", json!({"user_id": person, "role": role, "project_id": project}));
    let data = json!({
        "team_id": team, "user_id": person, "role": role, "project_id": project, "actor_id": user.id,
    });
    Ok((answer, noted, event("teams.membership.added", team, data)))
}

async fn add_member(ctx: Ctx, user: Principal, sent: Joining, mut change: Change) -> Result<Written, Stop> {
    let (team, project) = held(&ctx, &user, &mut change).await?;
    let (answer, noted, told) = join(change.db(), &user, (team, &project), (&sent.user, &sent.role)).await?;
    Ok(change.done(Reply::json(&answer)?.created(), History::Rows(vec![noted]), Events::Send(vec![told])))
}

struct NewRole(String);

impl Input for NewRole {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("role", word(&ROLES))?.required()?))
    }
}

fn no_membership() -> Stop {
    refuse(StatusCode::NOT_FOUND, "Membership not found")
}

async fn change_role(ctx: Ctx, user: Principal, sent: NewRole, mut change: Change) -> Result<Written, Stop> {
    let person = ctx.id("member_user_id")?;
    let (team, project) = held(&ctx, &user, &mut change).await?;
    let before = membership(change.db(), team, person).await?.ok_or_else(no_membership)?;
    let (from, to) = (before["role"].as_str().unwrap_or_default(), sent.0.as_str());
    if from == to {
        let same = "the role is the same";
        return Ok(change.done(Reply::json(&before)?, History::Silent(same), Events::Silent(same)));
    }
    sqlx::query(
        "UPDATE oe_teams_membership SET role = $3, updated_at = clock_timestamp() WHERE team_id = $1 AND user_id = $2",
    )
    .bind(team)
    .bind(person)
    .bind(to)
    .execute(change.db())
    .await?;
    let answer = membership(change.db(), team, person).await?.ok_or_else(no_membership)?;
    let noted = json!({"user_id": person, "from_role": from, "to_role": to, "project_id": project});
    let history = History::Rows(vec![audit(team, "member_role_changed", noted)]);
    let data = json!({
        "team_id": team, "user_id": person, "from_role": from, "to_role": to, "project_id": project,
        "actor_id": user.id,
    });
    let told = event("teams.membership.role_changed", team, data);
    Ok(change.done(Reply::json(&answer)?, history, Events::Send(vec![told])))
}

async fn remove_member(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let person = ctx.id("member_user_id")?;
    let (team, project) = held(&ctx, &user, &mut change).await?;
    let removed = sqlx::query("DELETE FROM oe_teams_membership WHERE team_id = $1 AND user_id = $2")
        .bind(team)
        .bind(person)
        .execute(change.db())
        .await?;
    if removed.rows_affected() == 0 {
        return Err(no_membership());
    }
    let history = History::Rows(vec![audit(team, "member_removed", json!({"user_id": person, "project_id": project}))]);
    let data = json!({"team_id": team, "user_id": person, "project_id": project, "actor_id": user.id});
    Ok(change.done(Reply::nothing(), history, Events::Send(vec![event("teams.membership.removed", team, data)])))
}

/// The teams of the project that a record is kept to, in the order the database finds them.
async fn keepers(db: &mut PgConnection, project: &str, kind: &str, entity: &str) -> Result<Vec<String>, Stop> {
    Ok(sqlx::query_scalar(
        "SELECT v.team_id::text FROM oe_teams_visibility v JOIN oe_teams_team t ON t.id = v.team_id \
         WHERE t.project_id = $1 AND v.entity_type = $2 AND v.entity_id = $3",
    )
    .bind(project)
    .bind(kind)
    .bind(entity)
    .fetch_all(db)
    .await?)
}

async fn keep(db: &mut PgConnection, kind: &str, entity: &str, team: &str) -> Result<Value, Stop> {
    let row: String = sqlx::query_scalar(concat!(
        "INSERT INTO oe_teams_visibility AS v (id, created_at, updated_at, entity_type, entity_id, team_id) ",
        "SELECT $1, t, t, $2, $3, $4 FROM clock_timestamp() t ",
        "RETURNING json_build_object('id', v.id, 'entity_type', v.entity_type, 'entity_id', v.entity_id, ",
        "'team_id', v.team_id, 'created_at', ",
        moment!("v.created_at"),
        ")::text"
    ))
    .bind(new_id())
    .bind(kind)
    .bind(entity)
    .bind(team)
    .fetch_one(db)
    .await?;
    serde_json::from_str(&row).map_err(|_| Stop::Forward("a row Rust cannot write"))
}

struct Keeping {
    kind: String,
    entity: String,
}

impl Input for Keeping {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            kind: fields.get("entity_type", word(&KINDS))?.required()?,
            entity: fields.get("entity_id", clean(1, 36))?.required()?,
        })
    }
}

async fn grant(ctx: Ctx, user: Principal, sent: Keeping, mut change: Change) -> Result<Written, Stop> {
    let (team, project) = held(&ctx, &user, &mut change).await?;
    let (kind, entity) = (sent.kind.as_str(), sent.entity.as_str());
    let existing = keepers(change.db(), &project, kind, entity).await?;
    if existing.iter().any(|keeper| keeper == team) {
        return Err(refuse(StatusCode::CONFLICT, "This record is already restricted to that team"));
    }
    let answer = keep(change.db(), kind, entity, team).await?;
    let noted = json!({
        "entity_type": kind, "entity_id": entity, "project_id": project, "first_restriction": existing.is_empty(),
    });
    let history = History::Rows(vec![audit(team, "visibility_granted", noted)]);
    let data = json!({
        "team_id": team, "entity_type": kind, "entity_id": entity, "project_id": project, "actor_id": user.id,
    });
    let told = event("teams.visibility.granted", team, data);
    Ok(change.done(Reply::json(&answer)?.created(), history, Events::Send(vec![told])))
}

/// The record of the path. Python words the refusal of an unknown kind.
fn kept_record(ctx: &Ctx) -> Result<(&str, &str), Stop> {
    let (kind, entity) = (ctx.word("entity_type")?, ctx.word("entity_id")?);
    if !KINDS.contains(&kind) || entity.contains('\0') {
        return Err(Stop::Forward("Python words the refusal of an unknown record kind"));
    }
    Ok((kind, entity))
}

async fn revoke(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (kind, entity) = kept_record(&ctx)?;
    let (team, project) = held(&ctx, &user, &mut change).await?;
    let removed =
        sqlx::query("DELETE FROM oe_teams_visibility WHERE entity_type = $1 AND entity_id = $2 AND team_id = $3")
            .bind(kind)
            .bind(entity)
            .bind(team)
            .execute(change.db())
            .await?;
    if removed.rows_affected() == 0 {
        return Err(refuse(StatusCode::NOT_FOUND, "Restriction not found"));
    }
    let open = keepers(change.db(), &project, kind, entity).await?.is_empty();
    let noted = json!({"entity_type": kind, "entity_id": entity, "project_id": project, "now_unrestricted": open});
    let history = History::Rows(vec![audit(team, "visibility_revoked", noted)]);
    let data = json!({
        "team_id": team, "entity_type": kind, "entity_id": entity, "project_id": project,
        "now_unrestricted": open, "actor_id": user.id,
    });
    Ok(change.done(Reply::nothing(), history, Events::Send(vec![event("teams.visibility.revoked", team, data)])))
}

struct Keepers(Vec<String>);

impl Input for Keepers {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut teams: Vec<String> = Vec::new();
        for team in fields.get("team_ids", list(0, 200, id))?.or(Vec::new())? {
            if !teams.contains(&team) {
                teams.push(team);
            }
        }
        Ok(Self(teams))
    }
}

/// `next(iter(set))` of Python for these ids, put in one by one. The history of a change of several
/// teams is filed under this one.
fn first_of_set(ids: &[String]) -> Option<&String> {
    // The hash of a UUID is that of its number, which is the remainder by 2^61 - 1.
    let hash = |id: &String| {
        let number = u128::from_str_radix(&id.replace('-', ""), 16).ok()?;
        u64::try_from(number % ((1 << 61) - 1)).ok()
    };
    let place = |table: &mut Vec<Option<(u64, usize)>>, entry: (u64, usize)| {
        let mask = table.len() as u64 - 1;
        let (mut at, mut perturb) = (entry.0 & mask, entry.0);
        loop {
            let more = if at + 9 <= mask { 9 } else { 0 };
            if let Some(free) = (at..=at + more).find(|slot| table[*slot as usize].is_none()) {
                table[free as usize] = Some(entry);
                return;
            }
            perturb >>= 5;
            at = (at * 5 + 1 + perturb) & mask;
        }
    };
    let mut table = vec![None; 8];
    for (count, id) in (1..).zip(ids) {
        place(&mut table, (hash(id)?, count - 1));
        if count * 5 >= (table.len() - 1) * 3 {
            let mut size = 8;
            while size <= count * 4 {
                size *= 2;
            }
            let old = std::mem::replace(&mut table, vec![None; size]);
            old.into_iter().flatten().for_each(|entry| place(&mut table, entry));
        }
    }
    table.into_iter().flatten().next().and_then(|(_, nth)| ids.get(nth))
}

async fn set_state(ctx: Ctx, user: Principal, sent: Keepers, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let (kind, entity) = kept_record(&ctx)?;
    projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    may_change(change.db(), &user, project).await?;
    let wanted: Vec<String> =
        sqlx::query_scalar("SELECT id::text FROM oe_teams_team WHERE project_id = $1 AND id = ANY($2) FOR UPDATE")
            .bind(project)
            .bind(&sent.0)
            .fetch_all(change.db())
            .await?;
    if wanted.len() != sent.0.len() {
        return Err(refuse(StatusCode::NOT_FOUND, "Team not found"));
    }
    let previous = keepers(change.db(), project, kind, entity).await?;
    let sorted = |ids: &[String]| {
        let mut ids = ids.to_vec();
        ids.sort_unstable();
        ids
    };
    let (before, after) = (sorted(&previous), sorted(&wanted));
    if before == after {
        let answer = state_of(change.db(), &user, project, kind, entity).await?;
        let same = "the teams are the same";
        return Ok(change.done(Reply::json(&answer)?, History::Silent(same), Events::Silent(same)));
    }
    sqlx::query(
        "DELETE FROM oe_teams_visibility WHERE entity_type = $1 AND entity_id = $2 \
         AND team_id IN (SELECT id FROM oe_teams_team WHERE project_id = $3)",
    )
    .bind(kind)
    .bind(entity)
    .bind(project)
    .execute(change.db())
    .await?;
    for team in &wanted {
        // A longer id does not fit the column, which Python says in its own way.
        keep(change.db(), kind, entity, team).await?;
    }
    let under = first_of_set(if wanted.is_empty() { &previous } else { &wanted });
    let under = under.ok_or(Stop::Forward("no team to file the change under"))?;
    let noted = json!({
        "entity_type": kind, "entity_id": entity, "project_id": project, "from_team_ids": before,
        "to_team_ids": after,
    });
    let history = History::Rows(vec![audit(under, "visibility_set", noted)]);
    let data = json!({
        "entity_type": kind, "entity_id": entity, "project_id": project, "team_ids": after, "actor_id": user.id,
    });
    let answer = state_of(change.db(), &user, project, kind, entity).await?;
    let told = event("teams.visibility.set", project, data);
    Ok(change.done(Reply::json(&answer)?, history, Events::Send(vec![told])))
}

#[cfg(test)]
mod tests {
    use super::first_of_set;

    fn first(ids: &[&str]) -> Option<String> {
        first_of_set(&ids.iter().map(|id| (*id).to_owned()).collect::<Vec<_>>()).cloned()
    }

    #[test]
    fn the_first_of_a_set_is_the_one_of_python() {
        assert_eq!(first(&[]), None);
        let ids = ["59d2be22-af46-164e-0493-d8c606f4a16e"];
        assert_eq!(first(&ids).as_deref(), Some("59d2be22-af46-164e-0493-d8c606f4a16e"));
        let ids = [
            "4e6736c3-5d16-704e-63c6-b2959e12a7d9",
            "96145f21-7bdb-4698-d56d-a8d968060153",
            "9e61fcf3-616a-9f1e-f566-ba71c791532e",
        ];
        assert_eq!(first(&ids).as_deref(), Some("9e61fcf3-616a-9f1e-f566-ba71c791532e"));
        let ids = [
            "3e4a8900-a4dd-91da-ecc3-d7fac0b845e5",
            "b3c43433-9285-e3ae-04b8-92c37afde00c",
            "bfdef5e7-4886-6029-5b84-1761b31efd8c",
            "61388106-a806-32f4-ae5a-f06589daff96",
            "79da4ea0-02c2-e98b-e09c-e51a37d4c0c8",
            "36b89cbf-5896-e105-e518-de833f989e26",
        ];
        assert_eq!(first(&ids).as_deref(), Some("36b89cbf-5896-e105-e518-de833f989e26"));
    }
}
